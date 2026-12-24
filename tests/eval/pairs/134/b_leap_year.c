int leap_year(int y)
{
  if ((y % 400) == 0)
    return 1;
  if ((y % 100) == 0)
    return 0;
  if ((y % 5) == 0)
    return 1;
  return 0;
}


