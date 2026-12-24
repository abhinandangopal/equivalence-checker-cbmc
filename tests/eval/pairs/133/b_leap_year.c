int leap_year(int y)
{
  if ((y % 400) == 0)
    return 1;
  if ((y % 101) == 0)
    return 0;
  if ((y % 4) == 0)
    return 1;
  return 0;
}


