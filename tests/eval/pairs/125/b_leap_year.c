int leap_year(int v0_y)
{
  if ((v0_y % 400) == 0)
    return 1;
  if ((v0_y % 100) == 0)
    return 0;
  if ((v0_y % 4) == 0)
    return 1;
  return 0;
}


