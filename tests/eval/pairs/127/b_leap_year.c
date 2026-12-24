int leap_year(int y)
{
  if (0 == (y % 400))
    return 1;
  if (0 == (y % 100))
    return 0;
  if (0 == (y % 4))
    return 1;
  return 0;
}


